package gateway

import (
	"encoding/csv"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// call sends one request the way a client does, through the public handler.
func call(h http.Handler, method, path, body string, headers map[string]string) *httptest.ResponseRecorder {
	r := httptest.NewRequest(method, path, strings.NewReader(body))
	for k, v := range headers {
		r.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func errorCode(t *testing.T, w *httptest.ResponseRecorder) string {
	t.Helper()
	var body struct {
		Error struct{ Code string }
	}
	if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
		t.Fatalf("%d %q: %v", w.Code, w.Body, err)
	}
	return body.Error.Code
}

var withToken = map[string]string{"Authorization": "Bearer right"}

func TestEveryRouteButHealthNeedsTheToken(t *testing.T) {
	e, _, _ := setup(t)
	routes := []struct{ method, path string }{
		{"GET", "/v1/car-status"}, {"GET", "/v1/signals"}, {"GET", "/v1/sessions"}, {"GET", "/v1/stats"},
		{"GET", "/v1/stream"}, {"POST", "/v1/query"}, {"POST", "/api/query"}, {"GET", "/no-such-route"},
	}
	for _, route := range routes {
		for _, given := range []string{"", "Bearer ", "Bearer wrong", "Bearer rightx", "right", "bearer right"} {
			w := call(e.Handler("right"), route.method, route.path, "{}", map[string]string{"Authorization": given})
			if w.Code != 401 || errorCode(t, w) != "unauthorized" {
				t.Errorf("%s with %q: %d %s", route.path, given, w.Code, w.Body)
			}
		}
	}
	if w := call(e.Handler("right"), "GET", "/healthz", "", nil); w.Code != 200 {
		t.Errorf("health: %d", w.Code)
	}
	if w := call(e.Handler("right"), "GET", "/v1/signals", "", withToken); w.Code != 200 {
		t.Errorf("right token: %d", w.Code)
	}
}

func TestAGatewayWithNoTokenSetLetsNobodyIn(t *testing.T) {
	e, _, _ := setup(t)
	for _, given := range []string{"", "Bearer ", "Bearer"} {
		if w := call(e.Handler(""), "GET", "/v1/signals", "", map[string]string{"Authorization": given}); w.Code != 401 {
			t.Errorf("%q: %d", given, w.Code)
		}
	}
}

func TestABadQueryBodyIsRefused(t *testing.T) {
	e, _, start := setup(t)
	good, _ := json.Marshal(request(start, "controls.apps"))
	if w := call(e.Handler("right"), "POST", "/v1/query", string(good), withToken); w.Code != 200 {
		t.Fatalf("good query: %d %s", w.Code, w.Body)
	}
	for name, body := range map[string]string{
		"not JSON":      "signals",
		"unknown field": `{"sql": "select 1"}`,
		"two requests":  string(good) + string(good),
		"too large":     strings.TrimSuffix(string(good), "}") + strings.Repeat(" ", 256*1024) + "}",
	} {
		w := call(e.Handler("right"), "POST", "/v1/query", body, withToken)
		if w.Code != 400 || errorCode(t, w) != "invalid_request" {
			t.Errorf("%s: %d %s", name, w.Code, w.Body)
		}
	}
}

func TestAnExportHasTheSampleInEachFormat(t *testing.T) {
	e, _, start := setup(t)
	body, _ := json.Marshal(request(start, "controls.apps", "controls.enabled"))
	ask := func(accept string) *httptest.ResponseRecorder {
		return call(e.Handler("right"), "POST", "/v1/query", string(body), map[string]string{"Authorization": "Bearer right", "Accept": accept})
	}

	w := ask("text/csv")
	rows, err := csv.NewReader(w.Body).ReadAll()
	if err != nil || len(rows) != 3 {
		t.Fatalf("CSV: %v %v", rows, err)
	}
	if got := strings.Join(rows[0], ","); got != "ts,sample_time_ns,signal,value" {
		t.Errorf("CSV header: %s", got)
	}
	values := map[string]string{}
	for _, row := range rows[1:] {
		values[row[2]] = row[3]
	}
	if values["controls.apps"] != "0" || values["controls.enabled"] != "false" {
		t.Errorf("CSV values: %v", values)
	}

	var page struct{ Data []struct{ Signal string } }
	if err := json.Unmarshal(ask("application/json").Body.Bytes(), &page); err != nil || len(page.Data) != 2 {
		t.Errorf("JSON: %+v %v", page, err)
	}
	if w := ask("application/vnd.apache.arrow.stream"); w.Code != 200 || w.Body.Len() == 0 {
		t.Errorf("Arrow: %d with %d bytes", w.Code, w.Body.Len())
	}
	if w := ask("image/png"); w.Code != 406 {
		t.Errorf("an unknown format: %d", w.Code)
	}
}
