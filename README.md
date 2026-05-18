# Glacis AI Webhook Ingestion Service

Production-style FastAPI backend for ingesting arbitrary vendor webhooks, acknowledging them quickly, normalizing shipment and invoice events through a strict schema, and maintaining entity lifecycle state under duplicate and out-of-order delivery.

The service stores every raw payload first for audit and replay, then processes the event asynchronously. SQLite is used for local simplicity, but the SQLAlchemy model boundaries are intentionally compatible with PostgreSQL.

## Architecture

```text
Vendor
  |
  | POST /webhooks/vendor
  v
FastAPI ingestion route
  |-- canonicalize JSON + sha256 payload_hash
  |-- compute idempotency_key
  |-- INSERT raw_webhook_events
  |-- return 202 Accepted
  |
  v
In-process background worker
  |-- load raw payload
  |-- normalize with OpenAI, Gemini, or local fallback
  |-- validate with Pydantic strict schemas
  |-- INSERT normalized_events
  |-- update entities projection
  |-- INSERT entity_state_history
```

## Why `202 Accepted` Immediately

Webhook providers expect sub-second acknowledgments and usually retry aggressively on timeouts. The endpoint does only deterministic local work: parse JSON, compute idempotency, persist the raw event, and schedule processing. It does not wait on OpenAI, state projection, or any slow downstream dependency.

This assessment uses FastAPI `BackgroundTasks` for local simplicity. Production would replace FastAPI `BackgroundTasks` with a durable queue like Celery/SQS.

## Why Raw Payloads Are Stored First

LLM calls can fail, model behavior can change, schemas can evolve, and bugs can happen in normalizers. Persisting `payload_json` before processing gives the system an audit trail and replay source. `POST /admin/replay/{raw_event_id}` resets a raw event for reprocessing.

## LLM Structured Outputs

When `OPENAI_API_KEY` is present, `OpenAINormalizer` calls OpenAI with a JSON Schema response format derived from `NormalizedEventPayload.model_json_schema()` and `strict: true`. That makes the model produce schema-adherent structured data rather than free-form JSON.

Gemini is also supported through `GeminiNormalizer`. It uses the official `google-genai` SDK with `application/json` structured output and the same Pydantic-derived JSON Schema. Both providers return through the same `Normalizer` interface, so ingestion, validation, persistence, and state projection are provider-agnostic.

When no key is present, `FallbackNormalizer` implements deterministic extraction for local development and tests. The interface is the same, so replacing the worker implementation does not affect ingestion or state management.

Provider selection is controlled by `LLM_PROVIDER`:

- `auto`: use OpenAI if `OPENAI_API_KEY` exists, else Gemini if `GEMINI_API_KEY` or `GOOGLE_API_KEY` exists, else fallback
- `openai`: require `OPENAI_API_KEY`
- `gemini`: require `GEMINI_API_KEY` or `GOOGLE_API_KEY`
- `fallback`: force deterministic local mode

## Schema Validation

Pydantic models define the normalization contract:

- `event_type`: `SHIPMENT`, `INVOICE`, or `UNCLASSIFIED`
- strict canonical states for shipment and invoice
- nullable nested shipment and invoice objects
- `confidence` constrained to `0..1`
- `extra="forbid"` on normalized payload models

The worker validates model output before writing `normalized_events`. Invalid output marks the raw event `FAILED` with an error message.

## Idempotency

The service canonicalizes incoming JSON with sorted keys and compact separators, then computes a SHA-256 `payload_hash`. The idempotency key is:

- `source:event_id` when a vendor event id exists
- otherwise the payload hash

`raw_webhook_events.idempotency_key` has a unique constraint. Exact duplicates return `202` with `duplicate=true` and are not reprocessed.

## Out-of-Order Handling

Entity state uses rank-based state machines:

Shipment:

- `PICKED_UP=10`
- `IN_TRANSIT=20`
- `OUT_FOR_DELIVERY=30`
- `DELIVERED=40`

Invoice:

- `ISSUED=10`
- `PAID=20`
- `VOIDED=90`
- `REFUNDED=100`

Every normalized state event is written to `entity_state_history`. The current entity projection only advances when the incoming state rank is greater than the current rank. Same-rank events use `occurred_at` as a tie breaker when available. Lower-rank late arrivals are retained in history but do not downgrade current state.

Terminal handling is conservative: `DELIVERED`, `VOIDED`, and `REFUNDED` are not downgraded. `PAID` can move to `REFUNDED`. `ISSUED` can move to `VOIDED`. This implementation does not allow `VOIDED` to move to `PAID`; in production that exception should be vendor-specific and likely require human review because it can represent either a correction event or a real business reversal.

## Database Schema

- `raw_webhook_events`: audit payload, source hint, payload hash, idempotency key, processing status, processing error, normalized event pointer
- `normalized_events`: validated normalized event, event type, entity key, canonical state, confidence, occurred timestamp, vendor event id
- `entities`: current shipment or invoice lifecycle projection
- `entity_state_history`: append-only state transition record with accepted/rejected reason

## Entity Keys

Shipment keys prefer transport document plus container, then BL plus container, then carrier/container/document fallbacks. Invoice keys prefer invoice/doc reference, then source plus linked BL plus amount.

Unclassified events do not create entities.

## Run Locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
make run
```

The API starts at `http://localhost:8000`.

LLM provider examples:

```bash
export LLM_PROVIDER=fallback

export LLM_PROVIDER=openai
export OPENAI_API_KEY=...
export OPENAI_MODEL=gpt-4.1-mini

export LLM_PROVIDER=gemini
export GEMINI_API_KEY=...
export GEMINI_MODEL=gemini-2.5-flash
```

With `uv`:

```bash
uv venv
source .venv/bin/activate
uv pip install -r requirements.txt
make run
```

## Run Tests

```bash
make test
```

The tests force `LLM_PROVIDER=fallback` so they do not depend on external credentials or model behavior.

## Seed Samples

```bash
make seed
```

Sample payloads live in `examples/sample_payloads.json` and `tests/fixtures/sample_payloads.json`.

## Example Requests

```bash
curl -X POST http://localhost:8000/webhooks/vendor \
  -H 'Content-Type: application/json' \
  -d @<(jq '.maersk_gate_in' examples/sample_payloads.json)

curl http://localhost:8000/events
curl http://localhost:8000/normalized-events
curl http://localhost:8000/entities
curl -X POST http://localhost:8000/admin/replay/1
```

## Tradeoffs for This Assessment

- Uses FastAPI background tasks instead of a durable queue.
- Uses SQLite and synchronous SQLAlchemy for clarity and local portability.
- Fallback normalizer is intentionally deterministic and sample-oriented, not a full vendor parser.
- Retry policy is minimal; failed events are marked for replay rather than retried with backoff.
- Webhook authentication and rate limiting are left as production roadmap items.
- OpenAI and Gemini calls are isolated behind an interface but not exercised in CI without credentials.

## Roadmap to Production

- Replace in-process background tasks with SQS, Kafka, Celery, or RQ.
- Move storage to PostgreSQL with real migrations via Alembic.
- Add dead-letter queue and bounded retries with exponential backoff.
- Add observability: structured logs, tracing, metrics, and per-stage latency.
- Version prompts, schemas, and model configuration.
- Add human review queue for low-confidence or high-impact events.
- Add vendor-specific adapters for authentication and pre-normalization hints.
- Implement webhook signature verification.
- Add rate limiting and abuse protection.
- Build a model evaluation dataset for regression testing.
- Expand replay tooling with batch filters and dry-run mode.
- Deploy with Docker and environment-specific configuration.

## Useful Endpoints

- `POST /webhooks/vendor`
- `GET /events`
- `GET /events/{id}`
- `GET /normalized-events`
- `GET /entities`
- `GET /entities/{entity_key}`
- `GET /health`
- `POST /admin/replay/{raw_event_id}`
