package gateway

import (
	"context"
	"fmt"
	"sort"
	"strings"

	sq "github.com/Masterminds/squirrel"
)

type latestValue struct {
	pool          string
	row           Row
	partition     int32
	offset, bytes int64
}

func unboundedLatest(r Request) bool {
	return r.Aggregate == "latest" && r.T0 == "" && r.DriveDay == nil && (r.T1 == "live" || r.T1 == "")
}

// One immutable observation per field survives ordinary ring eviction. Its
// separate frontier proves latest-state coverage, not raw-history coverage.
func (r *Ring) retainLatest(partition int32, offset int64, rows []LiveRow) {
	for _, live := range rows {
		for name, value := range live.Row.Values {
			if value == nil {
				continue
			}
			key := live.Pool + "/" + name
			old, exists := r.latest[key]
			if exists && old.row.NS > live.Row.NS {
				continue
			}
			row := Row{Time: live.Row.Time, NS: live.Row.NS, Session: live.Row.Session, Values: map[string]any{name: value}}
			cost := rowCost(row) + int64(len(key)+128)
			r.latestBytes += cost - old.bytes
			r.latest[key] = latestValue{pool: live.Pool, row: row, partition: partition, offset: offset, bytes: cost}
		}
	}
	if r.latestBytes > r.maxBytes {
		r.latest, r.latestBytes = map[string]latestValue{}, 0
		for p, next := range r.next {
			r.latestFloor[p] = next
		}
		r.latestFloor[partition] = offset + 1
	}
}

func (v *ringView) latestCovers(from Offsets) bool {
	r := v.ring
	r.mu.RLock()
	defer r.mu.RUnlock()
	if !v.status.Ready || !r.ready || r.generation != v.generation {
		return false
	}
	for p, floor := range v.latestFloor {
		if from[p] < floor || from[p] > v.next[p] {
			return false
		}
	}
	for p, off := range from {
		if next, ok := v.next[p]; !ok || off > next {
			return false
		}
	}
	return true
}

func (v *ringView) latestRows(from Offsets, pool string, start, end int64) ([]Row, bool) {
	if v.persistedOnly.Load() || !v.latestCovers(from) {
		return nil, false
	}
	rows := []Row{}
	for _, entry := range v.latest {
		if entry.pool != pool || entry.offset < from[entry.partition] {
			continue
		}
		// A future observation cannot prove the latest value before this bound.
		if entry.row.Time >= end {
			return nil, false
		}
		if entry.row.Time >= start {
			rows = append(rows, entry.row)
		}
	}
	if len(rows) > 0 {
		v.used.Store(true)
	}
	return rows, true
}

func latestRows(rows []Row, fields []Field) []Row {
	latest := map[string]Row{}
	for _, row := range rows {
		for _, field := range fields {
			value := row.Values[field.Name]
			if value == nil {
				continue
			}
			previous, exists := latest[field.Name]
			if !exists || row.NS > previous.NS || row.NS == previous.NS && row.Session != 0 {
				latest[field.Name] = Row{Time: row.Time, NS: row.NS, Session: row.Session, Values: map[string]any{field.Name: value}}
			}
		}
	}
	result := []Row{}
	for _, field := range fields {
		if row, ok := latest[field.Name]; ok {
			result = append(result, row)
		}
	}
	return result
}

// Indexed top-one lookups retain each field's own timestamp, including false,
// zero and empty arrays. UNION also removes identical rows selected by several fields.
func (s *postgresSnapshot) Latest(ctx context.Context, p Pool, from, to int64) ([]Row, error) {
	columns := []string{`"time"`, "sample_time_ns", "session_start_ms"}
	for _, f := range p.Fields {
		columns = append(columns, `"`+f.Name+`"`)
	}
	parts, arguments := []string{}, []any{}
	for _, f := range p.Fields {
		q := sq.Select(columns...).From("public."+p.Table).Where(sq.GtOrEq{`"time"`: from}).Where(sq.Lt{`"time"`: to}).Where(sq.NotEq{f.Name: nil}).OrderBy(`"time" DESC`, "sample_time_ns DESC", "session_start_ms DESC").Limit(1)
		sql, args, err := q.ToSql()
		if err != nil {
			return nil, err
		}
		parts = append(parts, "("+sql+")")
		arguments = append(arguments, args...)
	}
	query, err := sq.Dollar.ReplacePlaceholders(strings.Join(parts, " UNION "))
	if err != nil {
		return nil, err
	}
	tx, close, err := s.reader(ctx)
	if err != nil {
		return nil, err
	}
	defer close()
	rows, err := tx.Query(ctx, query, arguments...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	result := []Row{}
	for rows.Next() {
		values, err := rows.Values()
		if err != nil {
			return nil, err
		}
		row := Row{Time: values[0].(int64), NS: values[1].(int64), Session: values[2].(int64), Values: map[string]any{}}
		for i, field := range p.Fields {
			if values[i+3] != nil {
				row.Values[field.Name] = normalize(values[i+3])
			}
		}
		result = append(result, row)
	}
	return latestRows(result, p.Fields), rows.Err()
}

func (e *Engine) latestPool(ctx context.Context, snap Snapshot, view *ringView, p Pool, signals []Signal, r Request, from, to int64) (poolResult, error) {
	scope := fmt.Sprint(to)
	if unboundedLatest(r) {
		scope = "live"
	}
	key := fmt.Sprintf("latest/%s/%s/%v/%d/%s", e.Schema.StorageID, p.Table, p.Fields, from, scope)
	revision := datasetSignature(snap.Sessions())
	signature := externalSignature(snap.Sessions())
	if !unboundedLatest(r) {
		signature = revision
	}
	tailRead := func(offsets Offsets) ([]Row, bool) {
		if unboundedLatest(r) {
			return view.latestRows(offsets, p.Table, from, to)
		}
		return view.Read(offsets, p.Table, from, to)
	}
	entry, cached := e.Cache.baseline.Get(key)
	var tail []Row
	covered := false
	if cached && entry.Signature == signature && !view.persistedOnly.Load() {
		tail, covered = tailRead(entry.Offsets)
	}
	source := "ring"
	if !covered {
		source = "postgres"
		refresh := !cached || entry.Revision != revision
		if refresh {
			value, err := e.Cache.sharedRead(ctx, fmt.Sprintf("%s/%v/%v", key, snap.Sessions(), snap.Offsets()), func(ctx context.Context) (any, error) {
				if reader, ok := snap.(interface {
					Latest(context.Context, Pool, int64, int64) ([]Row, error)
				}); ok {
					return reader.Latest(ctx, p, from, to)
				}
				rows, err := snap.Read(ctx, p, from, to, nil)
				return latestRows(rows, p.Fields), err
			})
			if err != nil {
				return poolResult{}, err
			}
			e.Cache.Reads[3].Add(1)
			entry = &cachedSlab{Rows: value.([]Row), Offsets: snap.Offsets(), Signature: signature, Revision: revision}
		}
		// A persisted baseline is reusable by revision, even while Kafka is offline.
		if !view.persistedOnly.Load() {
			tail, covered = tailRead(snap.Offsets())
			if covered {
				copy := *entry
				copy.Offsets = snap.Offsets()
				entry = &copy
			}
		}
		if refresh || covered {
			e.Cache.baseline.Set(key, entry, rowsCost(entry.Rows)+int64(len(key))+512)
			e.Cache.baseline.Wait()
		}
	} else {
		e.Cache.Reads[0].Add(1)
	}
	if !covered {
		view.persistedOnly.Store(true)
		tail = nil
	}
	rows := latestRows(mergeRows(entry.Rows, tail, snap.Sessions(), p.Fields), p.Fields)
	result := poolResult{sources: []string{source}, data: []Observation{}}
	for _, row := range rows {
		for _, sig := range signals {
			if value := row.Values[strings.SplitN(sig.Name, ".", 2)[1]]; value != nil {
				result.data = append(result.data, observation(row.Time, row.NS, row.Session, sig.Name, value))
			}
		}
	}
	sort.Slice(result.data, func(i, j int) bool { return before(result.data[i].position, result.data[j].position) })
	return result, nil
}
