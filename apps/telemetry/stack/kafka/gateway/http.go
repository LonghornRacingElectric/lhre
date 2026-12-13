package gateway

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/csv"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"strings"
	"sync"
	"time"

	"golang.org/x/sync/singleflight"
)

func (e *Engine) Handler(token string) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/car-status", e.statusHTTP)
	if e.Feeds != nil {
		mux.HandleFunc("GET /v1/topics/{topic}", e.Feeds.Handler)
	}
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, map[string]any{"ok": true, "schema_version": e.Schema.Version, "storage_id": e.Schema.StorageID})
	})
	mux.HandleFunc("GET /v1/signals", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, map[string]any{"car": "artemis", "schema_version": e.Schema.Version, "signals": e.Schema.Signals, "pools": e.Schema.Pools})
	})
	mux.HandleFunc("GET /v1/sessions", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
		defer cancel()
		snap, err := e.Store.Snapshot(ctx, 0, time.Now().UnixMilli()+1)
		if err != nil {
			writeError(w, err)
			return
		}
		defer snap.Close(ctx)
		writeJSON(w, map[string]any{"sessions": snap.Sessions()})
	})
	mux.HandleFunc("GET /v1/stats", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, map[string]any{"ring": e.Cache.Ring.Stats(), "reads": map[string]uint64{"ring": e.Cache.Reads[0].Load(), "L1": e.Cache.Reads[1].Load(), "L2": e.Cache.Reads[2].Load(), "postgres": e.Cache.Reads[3].Load()}})
	})
	mux.HandleFunc("POST /api/query", e.queryHTTP)
	mux.HandleFunc("POST /v1/query", e.queryHTTP)
	mux.HandleFunc("GET /v1/stream", e.streamHTTP)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		if r.URL.Path != "/healthz" {
			expected := sha256.Sum256([]byte("Bearer " + token))
			actual := sha256.Sum256([]byte(r.Header.Get("Authorization")))
			if token == "" || subtle.ConstantTimeCompare(expected[:], actual[:]) != 1 {
				writeError(w, problem(401, "unauthorized", "A gateway bearer token is required"))
				return
			}
		}
		mux.ServeHTTP(w, r)
	})
}
func writeJSON(w http.ResponseWriter, value any) {
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(value)
}
func publicError(err error) *queryProblem {
	var p *queryProblem
	if !errors.As(err, &p) {
		log.Printf("query: %v", err)
		p = &queryProblem{503, "source_unavailable", "Telemetry source is unavailable"}
	}
	return p
}
func writeError(w http.ResponseWriter, err error) {
	p := publicError(err)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(p.Status)
	_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]any{"code": p.Code, "message": p.Message}})
}
func (e *Engine) queryHTTP(w http.ResponseWriter, r *http.Request) {
	var request Request
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 256*1024))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&request); err != nil {
		writeError(w, problem(400, "invalid_request", "Invalid or oversized query body"))
		return
	}
	var extra any
	if decoder.Decode(&extra) != io.EOF {
		writeError(w, problem(400, "invalid_request", "Expected one JSON request"))
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
	defer cancel()
	page, err := e.Query(ctx, request)
	if err != nil {
		writeError(w, err)
		return
	}
	w.Header().Set("X-Schema-Version", page.Schema)
	w.Header().Set("X-Query-Coverage", page.Coverage)
	w.Header().Set("X-Evaluated-At-Ms", fmt.Sprint(page.EvaluatedAt))
	w.Header().Set("X-Query-Provisional", fmt.Sprint(page.Provisional))
	if page.Next != nil {
		w.Header().Set("X-Next-Page-Token", *page.Next)
	}
	accept := r.Header.Get("Accept")
	if strings.Contains(accept, "application/vnd.apache.arrow.stream") {
		w.Header().Set("Content-Type", "application/vnd.apache.arrow.stream")
		if err := writeArrow(w, page); err != nil {
			log.Printf("query Arrow response: %v", err)
		}
		return
	}
	if strings.Contains(accept, "text/csv") {
		w.Header().Set("Content-Type", "text/csv")
		writer := csv.NewWriter(w)
		writer.UseCRLF = true
		_ = writer.Write([]string{"ts", "sample_time_ns", "signal", "value"})
		for _, row := range page.Data {
			data, _ := json.Marshal(row.Value)
			value := string(data)
			if s, ok := row.Value.(string); ok {
				value = s
			}
			_ = writer.Write([]string{row.TS, row.NS, row.Signal, value})
		}
		writer.Flush()
		return
	}
	if accept != "" && !strings.Contains(accept, "application/json") && !strings.Contains(accept, "*/*") {
		writeError(w, problem(406, "unsupported_format", "Use application/json or text/csv"))
		return
	}
	writeJSON(w, page)
}

// An unbounded live latest-value stream reads the ring's latest map on each
// tick, so it can tick faster. A bounded latest stream (t0 or drive_day) can
// fall back to a Postgres query, so it keeps the window tick. A window stream
// runs a range query on each tick. The tick adds up to one period of delay
// between ingest and the browser.
//
// Each query still opens a short Postgres snapshot. So that the faster tick
// does not multiply that load by the number of clients, unbounded latest
// streams with the same query share one result per tick (see sharedEvent).
const (
	latestStreamTick = 100 * time.Millisecond
	windowStreamTick = 250 * time.Millisecond
)

// newStreamTicker returns the tick channel of a stream and a function that
// stops it. It is a variable so that a test can record the tick period that
// streamHTTP asks for, and give a channel that never ticks.
var newStreamTicker = func(period time.Duration) (<-chan time.Time, func()) {
	ticker := time.NewTicker(period)
	return ticker.C, ticker.Stop
}

func streamTick(query Request) time.Duration {
	if unboundedLatest(query) {
		return latestStreamTick
	}
	return windowStreamTick
}

// streamEvent runs one stream query and encodes it as an SSE data or gap event.
func (e *Engine) streamEvent(ctx context.Context, query Request) []byte {
	page, err := e.query(ctx, query, true)
	var event any
	if err != nil {
		failure := publicError(err)
		event = map[string]any{"type": "gap", "code": failure.Code, "message": failure.Message}
	} else {
		event = map[string]any{"type": "data", "page": page}
	}
	data, _ := json.Marshal(event)
	return data
}

// sharesResult reports whether a stream can use a shared result. A shared
// result can be up to one tick old. A stream with t1 "live" runs again on the
// next tick, so it corrects that delay. A stream with t1 empty runs again only
// after new ingest, so it could keep an old value. It does not share.
func sharesResult(query Request) bool {
	return unboundedLatest(query) && query.T1 == "live"
}

// sharedStreams holds the last event of each unbounded latest query, so that
// streams with the same query run it at most once per tick.
type sharedStreams struct {
	mu     sync.Mutex
	last   map[string]sharedResult
	flight singleflight.Group
	now    func() time.Time
}

type sharedResult struct {
	at   time.Time
	data []byte
}

// sharedEvent returns an event for query that is at most maxAge old. Only one
// caller runs the query when many ask at the same time. The query does not use
// the caller's context, so a client that disconnects does not fail the others.
//
// The caller waits for the flight only while ctx is live. A client that
// disconnects during a slow query leaves at once, and sharedEvent returns nil.
func (e *Engine) sharedEvent(ctx context.Context, query Request, maxAge time.Duration) []byte {
	key, _ := json.Marshal(query)
	if data, ok := e.shared.fresh(string(key), maxAge); ok {
		return data
	}
	result := e.shared.flight.DoChan(string(key), func() (any, error) {
		return e.runShared(string(key), query, maxAge), nil
	})
	select {
	case r := <-result:
		return r.Val.([]byte)
	case <-ctx.Done():
		return nil
	}
}

// clock returns the time that shared results are aged by. A test can set now.
func (s *sharedStreams) clock() time.Time {
	if s.now != nil {
		return s.now()
	}
	return time.Now()
}

// fresh returns the stored result for key if it is younger than maxAge.
func (s *sharedStreams) fresh(key string, maxAge time.Duration) ([]byte, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	hit, ok := s.last[key]
	if !ok || s.clock().Sub(hit.at) >= maxAge {
		return nil, false
	}
	return hit.data, true
}

// runShared runs inside the singleflight. A caller can miss in sharedEvent and
// reach the flight after another flight stored a result. So runShared checks
// again and does not run a second query.
func (e *Engine) runShared(key string, query Request, maxAge time.Duration) []byte {
	s := &e.shared
	if data, ok := s.fresh(key, maxAge); ok {
		return data
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	data := e.streamEvent(ctx, query)
	now := s.clock()
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.last == nil {
		s.last = map[string]sharedResult{}
	}
	// Drop results that no stream can use, so old queries do not stay in memory.
	for k, v := range s.last {
		if now.Sub(v.at) > time.Second {
			delete(s.last, k)
		}
	}
	s.last[key] = sharedResult{now, data}
	return data
}

// The existing SSE transport carries unified query results. No per-client
// Kafka consumer or alternative streaming protocol is introduced.
func (e *Engine) streamHTTP(w http.ResponseWriter, r *http.Request) {
	var query Request
	raw := r.URL.Query().Get("query")
	if len(raw) > 16000 || json.Unmarshal([]byte(raw), &query) != nil {
		writeError(w, problem(400, "invalid_request", "query must contain a bounded JSON query"))
		return
	}
	if query.PageToken != "" {
		writeError(w, problem(400, "invalid_request", "Live subscriptions do not accept page tokens"))
		return
	}
	flusher, ok := w.(http.Flusher)
	if !ok {
		writeError(w, problem(503, "stream_unavailable", "Streaming is unavailable"))
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("X-Accel-Buffering", "no")
	changes, unsubscribe := e.Cache.Ring.Subscribe()
	defer unsubscribe()
	ticks, stop := newStreamTicker(streamTick(query))
	defer stop()
	dirty := true
	for {
		if dirty {
			var data []byte
			if sharesResult(query) {
				data = e.sharedEvent(r.Context(), query, latestStreamTick)
				if data == nil {
					return
				}
			} else {
				ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
				data = e.streamEvent(ctx, query)
				cancel()
			}
			if _, err := fmt.Fprintf(w, "data: %s\n\n", data); err != nil {
				return
			}
			flusher.Flush()
			dirty = false
		}
		select {
		case <-r.Context().Done():
			return
		case <-changes:
			// Coalesce native-rate notifications until the next display tick.
			select {
			case <-r.Context().Done():
				return
			case <-ticks:
				dirty = true
			}
		case <-ticks:
			if query.T1 == "live" {
				dirty = true
			}
		}
	}
}
