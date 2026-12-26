# DPDP Shield

**Redact Indian identifiers before text reaches an AI model.**

DPDP Shield detects Aadhaar numbers, PANs, UPI IDs, and phone numbers in free-form text. The filter runs locally and handles Unicode decimal digits, with context rules for English, Hinglish, Hindi, Kannada, Tamil, and Telugu.

[![Build and verification](https://github.com/PRAJWAL-exe/dpdp-shield/actions/workflows/verify-and-release.yml/badge.svg)](https://github.com/PRAJWAL-exe/dpdp-shield/actions/workflows/verify-and-release.yml)

[Quick start](#quick-start) · [Architecture](#architecture) · [Run the demo](#run-the-demo) · [Pipeline integration guide](docs/INTEGRATION.md)

[![DPDP Shield demo showing four scripts in the incoming message and four redaction placeholders in the delivered payload](docs/assets/demo-redaction.png)](docs/assets/demo-redaction.png)

The demo replaces four synthetic identifiers and preserves surrounding text such as `Order REF-2048 · ₹499` in the payload.

## Quick start

Requires Python 3.11 or newer. Install from this repository into your environment.

```bash
python -m pip install 'dpdp-shield @ git+https://github.com/PRAJWAL-exe/dpdp-shield.git'
printf '%s\n' 'nanna aadhaar 2012345678, PAN AAAAA0000A, UPI fixture@upi, WhatsApp 9XXXX 12345. Order REF-2048, total ₹499.' \
  | dpdp-shield
```

The example uses synthetic values. The CLI reads UTF-8 from stdin or a file. Add `--json` for redacted text, counts by identifier type, and the policy version. A rejected input exits with status `2` and leaves stdout empty.

## Use it in your pipeline

| Entry point | Use it for |
|---|---|
| `dpdp-shield` | Shell workflows, offline processing, and CI checks |
| `redact_text()` | Redacting a standalone string in Python |
| `ShieldedModel` | Checking every text field before your Python app calls a model |
| `POST /v1/chat` | Sending requests from any language through an authenticated OpenAI gateway |

The [pipeline integration guide](docs/INTEGRATION.md) includes working examples, the request schema, failure handling, and deployment checks.

```python
from dpdp_shield import ShieldedModel, TextMessage


def local_model(request):
    return request.messages[0].content


model = ShieldedModel(local_model)
print(model.send([TextMessage("user", "ನನ್ನ ಆಧಾರ್ XXXX XXXX ೧೨೩೪. Order REF-2048.")]))
```

```text
ನನ್ನ ಆಧಾರ್ [AADHAAR]. Order REF-2048.
```

## Architecture

[![Architecture showing the app entering DPDP Shield through Python or HTTP, passing through validation, normalization, detection, and redaction before dispatch, with a rejection path that makes zero model calls](docs/assets/architecture.svg)](https://raw.githubusercontent.com/PRAJWAL-exe/dpdp-shield/main/docs/assets/architecture.svg)

[Open full-size SVG](https://raw.githubusercontent.com/PRAJWAL-exe/dpdp-shield/main/docs/assets/architecture.svg) and use your browser’s zoom controls. The diagram stays sharp as you zoom in.

The [model adapter](src/dpdp_shield/gateway.py) assembles and checks every text field before calling its transport. The [filter](src/dpdp_shield/filter.py) detects identifiers on a normalized copy and uses the original spans to preserve the rest of the message. The [HTTP gateway](src/dpdp_shield/server.py) exposes the adapter through `POST /v1/chat`.

## Run the demo

```bash
python -m pip install 'dpdp-shield[server] @ git+https://github.com/PRAJWAL-exe/dpdp-shield.git'
dpdp-shield-demo
```

Open [the local demo](http://127.0.0.1:8876/). Choose **Four scripts** and click **Run pipeline**, or use **Step through** to inspect each stage. The demo uses the real filter and an in-process model stub. The **Rollout** tab simulates traffic shifts and rollback.

Choose **Blocked case** to see how an incomplete UPI payment link stops the request at detection with zero model calls.

[![DPDP Shield demo showing a malformed UPI payment link rejected at detection and zero model calls](docs/assets/demo-blocked.png)](docs/assets/demo-blocked.png)

## Coverage and rollout

- Typed placeholders preserve the surrounding message. Aadhaar, PAN, UPI, and phone masks are `[AADHAAR]`, `[PAN]`, `[UPI_ID]`, and `[PHONE]`.
- The gateway checks every input field supplied to it. The protected route rejects unsupported content and blocks dispatch on validation errors or scan limits.
- Spoken digits, malformed values, and unfamiliar UPI handles depend on recognized context. Attachments, arbitrary encodings, and other identifier types need their own controls. Validate the filter against your workflow before deployment.

See the [HTTP deployment guide](deploy/README.md), [staging and rollout runbook](deploy/RELEASE.md), and [project plan](PLAN.md).

## Verify from source

```bash
git clone https://github.com/PRAJWAL-exe/dpdp-shield.git
cd dpdp-shield
uv sync --locked --extra server
uv run --locked --extra server python -m unittest discover -s tests -v
uv run --locked dpdp-shield-eval
```

The evaluation uses synthetic data. For local end-to-end timing, capture-provider checks, and deployment drills, see the [staging rehearsal](deploy/RELEASE.md#staging-rehearsal).
