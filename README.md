# DPDP Shield

Redact Aadhaar numbers, PANs, UPI IDs, and phone numbers before an application sends text to an AI model. DPDP Shield runs locally and supports formatted identifiers across Unicode scripts, with context rules for English, Hinglish, Hindi, Kannada, Tamil, and Telugu.

```text
nanna aadhaar [AADHAAR], PAN [PAN], UPI [UPI_ID], WhatsApp [PHONE]. Order REF-2048, total ₹499.
```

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

## Watch it work

```bash
python -m pip install 'dpdp-shield[server] @ git+https://github.com/PRAJWAL-exe/dpdp-shield.git'
dpdp-shield-demo
```

Open [the local demo](http://127.0.0.1:8876/). Watch the message move through **Receive, Normalize, Detect, Redact, and Dispatch**. Try a mixed-script example or a malformed request that stops with zero model calls. The demo uses the real filter and an in-process model stub. The Rollout tab simulates traffic shifts and rollback.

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
