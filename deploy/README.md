# DPDP Shield Phase II

Phase II adds an authenticated, text-only HTTP gateway for one application workflow. The gateway accepts the fully assembled prompt, filters each supported text field and sends a new request to the configured model. The model provider receives sanitized text and fixed generation settings. The gateway emits aggregate counters and has no prompt store.

```mermaid
flowchart LR
    App[Application on internal network] --> Gateway[Authenticated DPDP Shield]
    Gateway -->|Validated and redacted| OpenAI[OpenAI Responses API]
    Gateway -->|Invalid, too large, busy or timed out| Block[Local error]
    Gateway --> Metrics[Aggregate metrics]
```

## Try the HTTP path locally

Run the following in the repository. Demo mode echoes the checked text and makes no provider request.

```bash
uv sync --locked --extra server
export DPDP_GATEWAY_TOKEN=local-demo-token-for-dpdp-shield
uv run --locked --extra server dpdp-shield-serve --demo
```

In a second terminal, send a synthetic request.

```bash
curl --fail-with-body http://127.0.0.1:8080/v1/chat \
  -H 'Authorization: Bearer local-demo-token-for-dpdp-shield' \
  -H 'Content-Type: application/json' \
  --data-binary '{"messages":[{"role":"user","content":["ఆధార్ సంఖ్య: XXXX ","XXXX ౧౨౩౪ | பான் எண்: AAAAA௦௦௦௦A | ಯುಪಿಐ ಐಡಿ: shield.fixture@newhandle | फ़ोन: ९XXXX १२३४५"]}]}'
```

The decoded response's `text` is `ఆధార్ సంఖ్య: [AADHAAR] | பான் எண்: [PAN] | ಯುಪಿಐ ಐಡಿ: [UPI_ID] | फ़ोन: [PHONE]`.

## Integrate a provider

- Set `OPENAI_API_KEY` for the gateway and set `DPDP_MODEL` to an approved model ID. Generate a random gateway bearer token for `DPDP_GATEWAY_TOKEN`. The gateway also accepts mounted secret paths as `OPENAI_API_KEY_FILE` and `DPDP_GATEWAY_TOKEN_FILE`.
- Start `dpdp-shield-serve` without `--demo`. It constructs a nonstreaming HTTPS request to a fixed OpenAI Responses API destination with `store: false`. Review the provider's application-state and abuse-monitoring controls for the selected project. [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create) · [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)
- Connect a trusted backend to this service. Have the backend set message roles, attach any conversation history and retrieval data, and place fragments of one logical text field in a single `content` list. Tool-result text is forwarded as user-role context. If the backend concatenates fragments into one field, pass that assembled field through the gateway.
- Give the application the gateway credential only. Give the gateway the provider credential and omit both credentials from application logs. Use TLS at the ingress or service mesh for traffic crossing hosts. Turn off body, query-string, sensitive-header and stack-local capture at the application, proxy and gateway boundary. The gateway's default bind is loopback. The Compose reference publishes a loopback port for testing and exposes the gateway internally by service name.

| Endpoint | Behavior |
|---|---|
| `POST /v1/chat` | Bearer-authenticated JSON with exactly a `messages` array. Each item has `role` and text `content` or an array of contiguous text chunks. It returns `{"text":"…"}` or a safe error code and message. |
| `GET /healthz` | Local process health. |
| `GET /metrics` | Bearer-authenticated, process-local counts for requests, provider attempts, errors and redactions. Latency buckets use an inclusive upper bound in milliseconds and an `overflow` bucket. |

The API accepts uncompressed JSON. The HTTP body limit accounts for escaping overhead and the logical model-input limit is 256 KiB, with 64 KiB per assembled field. A slot limit caps concurrent scans and provider calls. Attachments, caller-provided model settings, provider-side conversation IDs and unrecognized fields are rejected. A transient provider error returns HTTP 502. When a caller retries, it resends the original request to the gateway and the gateway scans it again. Callers that retry can receive more than one model completion if the first upstream outcome is ambiguous.

## Network isolation

`compose.yaml` puts the application on `app_only` and the gateway on both `app_only` and `provider_egress`. The internal bridge uses isolated gateway mode so the application network has no external default route or IPv4 bridge address on the host. Use a Docker Engine that supports this bridge mode. Keep the protected application on `app_only` alone. [Docker bridge isolation](https://docs.docker.com/engine/network/port-publishing/)

With the model settings available to Compose, start the service and run the network probe from the application-only network. The probe requests health, checks that chat requires authentication and checks both routing tables. It sends no model request.

```bash
docker compose up --build -d gateway
docker compose --profile verify run --rm isolation-check
```

For a live environment, verify isolation again after ingress and app changes. Confirm the application's approved workflow cannot get a provider credential or reach the provider through another egress route. Keep provider credentials, TLS config and network policy in the deployment's managed controls. If a gateway build needs rollback, restore an enforcing version or disable model access for the affected route.

## Verify quality and capture behavior

```bash
uv run --locked --extra server python -m unittest discover -s tests -v
uv run --locked dpdp-shield-eval --benchmark
```

The integration suite starts the real HTTP gateway and a loopback capture provider. It checks the full serialized payload and a replay after a simulated provider failure. Unsupported content, failed scans and saturation are tested without dispatch. Keep the development and holdout samples offline because some generated formats could coincide with assigned identifiers.

The versioned holdout generates 4,400 positive examples for recall, another 4,400 for precision, and 1,320 clean near misses. It reports full-span recall and exact-span precision, Wilson 95% intervals, per-language and per-format recall, and false redactions on clean messages. `--development` uses a separate generator partition for tuning. The report fingerprints the corpus and exits with status 1 when a quality gate fails. Local `--benchmark` timings use a synthetic fixture and a stub provider. The host workload evaluation at forecast peak and twice peak is part of staging.

### Phase II verification

- All 30 tests passed. The HTTP capture saw identical sanitized payloads on the initial call and on the retry. Failure responses and aggregate metrics omitted the raw fixtures.
- The frozen corpus fingerprint is `ecf851a422455b4589911a78944f761d0e45605d09cdf009e08e3562ad0395d2`. Each entity scored 1,100 of 1,100 for synthetic recall and precision, with a 95% Wilson interval of 99.65% to 100%. The 1,320 clean examples had zero false redactions.
- Local synthetic timing was 1.39 ms p95 for 4 KiB, 36.44 ms p99 for 64 KiB and 70.10 ms for one 256 KiB stub request. These results describe the local run.
- The Docker image built successfully. With the reference two-network topology, the application reached the authenticated gateway, lacked an external default route and could not open a TCP connection to the mock provider. The gateway could connect to that provider.

Record the gateway version, policy version, holdout fingerprint, measured accuracy, real workload and dependency review, isolation probe, provider settings review and enforcing rollback rehearsal before a pilot. Application owners still need to select and verify the production integration, and Privacy/SRE own launch sign-off. The reference gateway handles text and the four identifier classes. The rollout should account for the application's other content types and sensitive fields. [Delivery and release gates](../PLAN.md)
