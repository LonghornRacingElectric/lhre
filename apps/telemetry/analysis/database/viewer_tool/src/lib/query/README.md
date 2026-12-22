# Artemis query clients

`gateway.ts` authenticates viewer sessions or script tokens and proxies the
shared Go gateway. `client.ts` supplies server-side paged reads for analysis and
exports. `live.ts` adapts gateway streams to existing viewer event shapes;
Artemis routes open no Kafka consumers. Logical dashboard topics normalize the
native gateway stream into latest-value widget shapes. Explicit derived JSON
topics remain available for processors. Historical raw queries preserve fresh
field presence and nanosecond identity.
Disconnecting a viewer stream immediately stops its heartbeat and upstream
readers.
Native SSE forwards gateway freshness in status and sample messages, including
status changes when no new sample arrives. Catch-up status keeps the connection
usable; coverage gaps remain errors. The latest-value adapter suppresses repeated
samples from replacement windows. Paged reads discard their accumulated result
when the gateway returns `409 query_changed`; callers restart the read explicitly.
Artemis channel discovery and historical selection use deployed catalog metadata;
the generated local storage contract remains a default width hint, not discovery.

Set `QUERY_GATEWAY_URL` (default `http://127.0.0.1:8090`) and `QUERY_API_TOKEN` in
the viewer server environment. `setup.ts` holds the error text for a missing
token, a gateway that does not answer and a gateway that refuses the token. Each
message gives the next step. A gateway 401 becomes a viewer 502 with code
`gateway_token_mismatch`, because the browser cannot fix it by a new sign-in. The public query routes require a signed-in
viewer session or a matching bearer token. Internal analysis calls attach that
token on the server. Service credentials never reach browser bundles.

`POST /api/query` supports raw history, generated pool selection, drive-day/time
bounds, mean/min/max/last buckets, JSON/CSV/Arrow exports and signed continuation.
`GET /api/query/signals`, `/sessions` and `/stream` provide discovery and live
windows. The gateway owns request limits, cursors, source coverage and caches.
See its [API and configuration](../../../../../../stack/kafka/gateway/README.md).

`npm run test:query` runs the gateway's Bazel functionality tests. Docker-backed
verification also exercises the real Kafka/writer/Grafana path. There is one
query implementation; the viewer contains only its clients and adapters.
